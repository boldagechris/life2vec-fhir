"""Transparency-layer CLI.

  python -m provenance list
  python -m provenance export   --inference-run ID   -> var/fhir/<ID>/{bundle,transaction}.json
  python -m provenance validate --bundle FILE        -> L1 (HL7 validator) + L2 (application rules)
  python -m provenance publish  --bundle FILE        -> transaction to HAPI (only after it passes validation)
  python -m provenance fetch    --bundle FILE        -> read the same resources back from HAPI, re-check L2
"""

import argparse
import json
from pathlib import Path

from adapters.fhir.bundle import collection, transaction

from .lineage import build, resolve
from .manifest import ManifestStore


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m provenance")
    parser.add_argument("command", choices=["list", "export", "validate", "publish", "fetch"])
    parser.add_argument("--inference-run")
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--var", type=Path, default=Path("var"), help="workspace root (manifests, fhir)")
    args = parser.parse_args()
    store = ManifestStore(args.var / "manifests")
    if args.command in ("validate", "publish", "fetch") and args.bundle is None:
        latest = store.find(kind="inference")[-1].run_id  # jobs run serially, so "latest" is unambiguous
        args.bundle = args.var / "fhir" / latest / "bundle.json"

    if args.command == "list":
        for m in store.all():
            print(f"{m.started_at}  {m.kind:16} {m.run_id}  {m.model.version if m.model else ''}")
    elif args.command == "export":
        run_id = args.inference_run or store.find(kind="inference")[-1].run_id
        built = build(resolve(store, run_id), store)
        out = args.var / "fhir" / run_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "bundle.json").write_text(json.dumps(collection(built.resources, run_id), indent=2))
        (out / "transaction.json").write_text(json.dumps(transaction(built.resources), indent=2))
        from .graph import build_graph

        (out / "graph.json").write_text(json.dumps(build_graph(collection(built.resources, run_id)), indent=2))
        print(out / "bundle.json")
    elif args.command == "publish":
        from adapters.fhir.server import HapiClient

        report_path = args.bundle.with_name("validation-report.json")
        report = json.loads(report_path.read_text()) if report_path.exists() else None
        if not report or not (report["L1_hl7_validator"]["gate_passed"] and report["L2_application_rules"]["passed"]):
            raise SystemExit(f"refusing to publish: run `python -m provenance validate --bundle {args.bundle}` first and fix failures")
        # One atomic transaction; with patient-level outputs (tens of thousands of references to check for
        # referential integrity) HAPI needs minutes, far beyond the client's default timeout
        client = HapiClient(timeout=1800)
        tx = json.loads(args.bundle.with_name("transaction.json").read_text())
        resp = client.transaction(tx)
        if not resp.ok:
            raise SystemExit(f"HAPI rejected the transaction (HTTP {resp.status}): {json.dumps(resp.issues())[:2000]}")
        statuses = [e["response"]["status"] for e in resp.body["entry"]]
        print(f"published {len(statuses)} resources to {client.base}: " + ", ".join(sorted(set(statuses))))
    elif args.command == "fetch":
        from adapters.fhir.server import HapiClient, fetch_bundle

        from .checks import check_bundle
        from .graph import key

        local = json.loads(args.bundle.read_text())
        remote = fetch_bundle(HapiClient(), [key(e["resource"]) for e in local["entry"]])
        out = args.bundle.with_name("server-bundle.json")
        out.write_text(json.dumps(remote, indent=2))
        l2 = check_bundle(remote, store)
        print(f"fetched {len(remote['entry'])} resources -> {out}; L2 on server copy: "
              f"{'PASS' if l2['passed'] else 'FAIL'} ({len(l2['violations'])} violations)")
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
