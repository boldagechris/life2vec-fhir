"""Transparency-layer CLI.

  python -m provenance list
  python -m provenance export   --inference-run ID   -> var/fhir/<ID>/{bundle,transaction}.json
  python -m provenance validate --bundle FILE        -> L1 (HL7 validator) + L2 (application rules)
"""

import argparse
import json
from pathlib import Path

from adapters.fhir.bundle import collection, transaction

from .lineage import build, resolve
from .manifest import ManifestStore


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m provenance")
    parser.add_argument("command", choices=["list", "export", "validate"])
    parser.add_argument("--inference-run")
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--manifests", type=Path, default=Path("var/manifests"))
    parser.add_argument("--out", type=Path, default=Path("var/fhir"))
    args = parser.parse_args()
    store = ManifestStore(args.manifests)

    if args.command == "list":
        for m in store.all():
            print(f"{m.started_at}  {m.kind:16} {m.run_id}  {m.model.version if m.model else ''}")
    elif args.command == "export":
        run_id = args.inference_run or store.find(kind="inference")[-1].run_id
        built = build(resolve(store, run_id), store)
        out = args.out / run_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "bundle.json").write_text(json.dumps(collection(built.resources, run_id), indent=2))
        (out / "transaction.json").write_text(json.dumps(transaction(built.resources), indent=2))
        from .graph import build_graph

        (out / "graph.json").write_text(json.dumps(build_graph(collection(built.resources, run_id)), indent=2))
        print(out / "bundle.json")
    else:
        from .checks import check_bundle
        from adapters.fhir.validation import validate

        bundle = json.loads(args.bundle.read_text())
        l1 = validate([args.bundle])
        l2 = check_bundle(bundle, store)
        report = {"bundle": str(args.bundle), "L1_hl7_validator": l1.to_json(), "L2_application_rules": l2}
        path = args.bundle.with_name("validation-report.json")
        path.write_text(json.dumps(report, indent=2))
        errors = l1.errors()
        print(f"L1 {l1.validator} ({l1.ig}): executed={l1.executed} errors={len(errors)} "
              f"warnings={sum(i.severity == 'warning' for i in l1.issues)}")
        print(f"   official conformance: {'PASS' if l1.passed else 'FAIL'}; "
              f"gate (escalated IG-invariant/profile warnings): {'PASS' if l1.gate_passed else 'FAIL'}")
        for i in errors + l1.escalated():
            print(f"  {i.severity.upper()} {i.expression[:1]} {i.message[:200]}")
        print(f"L2 application rules: {'PASS' if not l2['violations'] else 'FAIL'} ({len(l2['violations'])} violations)")
        for v in l2["violations"]:
            print(f"  {v['rule']}: {v['message']}")
        print(f"report={path}")
        raise SystemExit(0 if l1.gate_passed and not l2["violations"] else 1)


if __name__ == "__main__":
    main()
