#!/usr/bin/env python3
"""Prepare/inspect a saved-control model screen; run is explicit and budget gated."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v3.execution_budget import ExecutionBudget
from v3.model_cost_adapter import prepare_screen, preflight_screen, run_screen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="Local source/lineage review only; no calls")
    prepare.add_argument("--runtime-root", type=Path, required=True)
    prepare.add_argument("--original-plan", required=True)
    prepare.add_argument("--original-pair", required=True)
    prepare.add_argument("--output", type=Path, required=True)
    prepare.add_argument("--candidate", choices=("gpt-6.2-sol", "gpt-6.1-terra"), default="gpt-6.2-sol")
    prepare.add_argument("--max-calls-per-arm", type=int, default=40)
    for name in ("inspect", "run"):
        item = sub.add_parser(name)
        item.add_argument("--runtime-root", type=Path, required=True)
        item.add_argument("--adapter-manifest", type=Path, required=True)
        if name == "run":
            item.add_argument("--arm", choices=("without_history", "with_history"), required=True)
            item.add_argument("--trial-record", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        result = prepare_screen(args.runtime_root, args.original_plan, args.original_pair,
                                args.output, candidate=args.candidate, max_calls_per_arm=args.max_calls_per_arm)
    elif args.command == "inspect":
        adapter, manifest = preflight_screen(args.adapter_manifest, runtime_root=args.runtime_root)
        budget = ExecutionBudget(args.runtime_root / "execution_budget.json").status()
        result = {"source_and_lineage_checks": "passed", "provider_calls": 0,
                  "budget_cap_usd": budget["max_usd"], "accounting": budget["accounting"],
                  "live_execution_started": False, "model_admitted": False}
    else:
        result = run_screen(args.adapter_manifest, args.arm, runtime_root=args.runtime_root,
                            trial_path=args.trial_record)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
