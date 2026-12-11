"""Phase 6 scientific evaluation CLI.

  python -m evaluation completeness      -> var/evaluation/completeness.json
  python -m evaluation interoperability  -> var/evaluation/interoperability.json (runs the HL7 validator, needs HAPI)
  python -m evaluation governance        -> var/evaluation/governance.json (gap G-12 experiment; validator + HAPI $validate)
  python -m evaluation ig                -> var/evaluation/ig.json (the IG's narrative SHALL/SHOULD/MAY, per export)
  python -m evaluation rocrate           -> var/evaluation/rocrate.json (same lineage as a Process Run Crate; completeness side by side)
  python -m evaluation reproducibility   -> var/evaluation/reproducibility.json (two full pipeline replicates)
  python -m evaluation all

``--results DIR`` also writes compact copies for the repository (docs/results/).
"""

import argparse
import json
from pathlib import Path

from provenance.lineage import build, resolve
from provenance.manifest import ManifestStore


def completeness(var: Path) -> dict:
    from . import completeness as c

    store = ManifestStore(var / "manifests")
    run_id = store.find(kind="inference")[-1].run_id
    lineage = resolve(store, run_id)
    if not lineage.analyses:
        raise SystemExit("no analysis run for the latest inference; run `make hypotheses export` first")
    roles = build(lineage, store).roles
    manifests = {"inference": lineage.inference, "analysis": lineage.analyses[-1], "training": lineage.training,
                 "preprocessing": lineage.preprocessing, "data-generation": lineage.data_generation}
    if lineage.evaluation:
        manifests["evaluation"] = lineage.evaluation
    out = {}
    for source, name in [("export", "bundle.json"), ("server", "server-bundle.json")]:
        path = var / "fhir" / run_id / name
        if path.exists():
            out[source] = {"bundle": str(path), **c.evaluate(json.loads(path.read_text()), roles, manifests)}
        else:
            out[source] = {"bundle": str(path), "available": False,
                           "note": "not found; run `make fetch` after publishing" if source == "server" else "run `make export`"}
    return out


def compact(name: str, report: dict) -> dict:
    """Repository copy: summaries, plus one full output per category for completeness."""
    if name != "completeness":
        return report
    out = {}
    for source, r in report.items():
        if "outputs" not in r:
            out[source] = r
            continue
        examples = {}
        for o in r["outputs"]:
            if o["category"] in examples:
                continue
            # Attachment-level values are only counted: listing 70+ package names adds nothing
            fields = [{**f, "values": {p: v for p, v in f["values"].items() if v["level"] != "attachment"}}
                      for f in o["fields"]]
            examples[o["category"]] = {**o, "fields": fields}
        out[source] = {"bundle": r["bundle"], "method": r["method"], "summary": r["summary"],
                       "example_output_per_category": examples}
    return out


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evaluation")
    parser.add_argument("command", choices=["completeness", "interoperability", "governance", "ig", "rocrate", "reproducibility", "all"])
    parser.add_argument("--var", type=Path, default=Path("var"))
    parser.add_argument("--results", type=Path, help="also write compact copies here (e.g. docs/results)")
    parser.add_argument("--n-persons", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--inference-run", help="rocrate: lineage to export (default: the latest inference)")
    args = parser.parse_args()
    names = ["completeness", "interoperability", "governance", "ig", "rocrate", "reproducibility"] if args.command == "all" else [args.command]
    out_dir = args.var / "evaluation"
    out_dir.mkdir(parents=True, exist_ok=True)

    for name in names:
        if name == "completeness":
            report = completeness(args.var)
            for source, r in report.items():
                for cat, s in r.get("summary", {}).items():
                    if cat != "upstream_runs":
                        print(f"[{source}] {cat}: {s['n_outputs']} outputs, chain complete={s['chain_complete_via_fhir']}, "
                              f"fields {s['fields_by_level']}")
        elif name == "interoperability":
            from .interoperability import evaluate

            store = ManifestStore(args.var / "manifests")
            report = evaluate(args.var / "fhir" / store.find(kind="inference")[-1].run_id / "bundle.json")
            for k in ("L1_export", "L1_server_copy"):
                if k in report:
                    v = report[k]
                    print(f"{k}: executed={v['executed']} errors={v.get('errors')} warnings={v.get('warnings')} "
                          f"gate={v.get('project_gate_passed')}")
            if "roundtrip" in report:
                rt, nav = report["roundtrip"], report["navigation"]
                uc3 = nav["use_case_3_model_discovery"]
                print(f"use case 3: Provenance?agent= {uc3['provenance_by_agent']['found']}/"
                      f"{uc3['provenance_by_agent']['expected_in_export']}, Observation?device= "
                      f"{uc3['observation_by_device']['found']}/{uc3['observation_by_device']['expected_in_export']}")
                print(f"round trip: {rt['identical_after_normalisation']}/{rt['resources']} identical; "
                      f"Provenance?target=: {nav['provenance_by_target']['with_ai_provenance']}/"
                      f"{nav['provenance_by_target']['outputs']}; _security: "
                      f"{nav['security_search']['found_by_security_search']}/{nav['security_search']['ai_outputs_in_export']}")
            else:
                print(report["server"]["note"])
        elif name == "ig":
            from adapters.fhir.bundle import collection

            from .ig_requirements import check

            store = ManifestStore(args.var / "manifests")
            report = {"ig": "hl7.fhir.uv.aitransparency#1.0.0",
                      "page": "https://hl7.org/fhir/uv/aitransparency/en/requirements.html", "exports": {}}
            # Every exported lineage, built with the current code (registry and, when present, Synthea)
            for schema, prefix in (("synthetic-registry/1", "synthetic-registry"), ("synthea-clinical/1", "synthea")):
                runs = [m for m in store.find(kind="inference") if m.dataset.dataset_id.startswith(prefix)]
                if not runs:
                    continue
                built = build(resolve(store, runs[-1].run_id), store)
                rows = check(collection(built.resources, runs[-1].run_id), built.roles)
                report["exports"][schema] = {"inference_run": runs[-1].run_id, "resources": len(built.resources),
                                             "checks": rows, "failed": [r["id"] for r in rows if r["result"] is False]}
                print(f"{schema}: {sum(r['result'] is True for r in rows)} passed, "
                      f"{len(report['exports'][schema]['failed'])} failed, "
                      f"{sum(r['result'] is None for r in rows)} informational / by inspection")
        elif name == "rocrate":
            from .rocrate import compare, export, validate

            store = ManifestStore(args.var / "manifests")
            run_id = args.inference_run or store.find(kind="inference")[-1].run_id
            crate = export(store, run_id, (args.var / "evaluation" / "rocrate" / "crate"))
            report = {"inference_run": run_id, "crate": str(crate.relative_to(Path.cwd())) if crate.is_relative_to(
                Path.cwd()) else str(crate), "validation": validate(crate), "comparison": compare(store, run_id, crate)}
            v = report["validation"]
            print(f"crate: required {'valid' if v['required']['valid'] else 'INVALID'}, recommended "
                  f"{'valid' if v['recommended']['valid'] else str(len(v['recommended']['unmet_requirements'])) + ' unmet'}")
            for producing, c in report["comparison"].items():
                print(f"{producing}: FHIR {c['fhir_levels']} | RO-Crate {c['rocrate_levels']}")
        elif name == "governance":
            from adapters.fhir.server import HapiClient

            from .governance import evaluate

            store = ManifestStore(args.var / "manifests")
            run_id = store.find(kind="inference")[-1].run_id
            roles = build(resolve(store, run_id), store).roles
            report = evaluate(json.loads((args.var / "fhir" / run_id / "bundle.json").read_text()), roles, HapiClient())
            for v, res in report["variants"].items():
                server = res.get("hapi_validate")
                print(f"{v}: L1 errors={res['L1_errors_total']}, issues on changed resources="
                      f"{len(res['L1_issues_on_changed_resources'])}"
                      + (f", HAPI $validate errors={sum(len(x['errors']) for x in server)}" if server else ""))
        else:
            from .reproducibility import evaluate

            report = evaluate((args.var / "evaluation" / "reproducibility").resolve(), args.n_persons, args.seed)
            same = sum(a["identical"] for a in report["artefacts"].values())
            print(f"reproducibility: {same}/{len(report['artefacts'])} artefacts identical; FHIR export "
                  f"{report['fhir_export']['identical_resources']}/{report['fhir_export']['resources_a']} resources identical")
        (out_dir / f"{name}.json").write_text(json.dumps(report, indent=2))
        print(f"-> {out_dir / f'{name}.json'}")
        if args.results:
            args.results.mkdir(parents=True, exist_ok=True)
            (args.results / f"evaluation-{name}.json").write_text(json.dumps(compact(name, report), indent=2) + "\n")


if __name__ == "__main__":
    main()
