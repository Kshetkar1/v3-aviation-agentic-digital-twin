#!/usr/bin/env python3
"""Prepare or explicitly execute a bounded mixed-stage development screen."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v3.mixed_model_runner import prepare_mixed, validate_mixed, run_mixed

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--runtime-root', type=Path, required=True)
    p.add_argument('--original-plan', required=True); p.add_argument('--original-pair', required=True)
    p.add_argument('--output', type=Path, required=True); p.add_argument('--anchor-manifest', type=Path, required=True); p.add_argument('--historical-engine-backup', type=Path, required=True)
    for action in ('inspect', 'run'):
        p = sub.add_parser(action); p.add_argument('--runtime-root', type=Path, required=True)
        p.add_argument('--manifest', type=Path, required=True)
        if action == 'run':
            p.add_argument('--arm', choices=('without_history','with_history'), required=True)
            p.add_argument('--authorization', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'prepare': result = prepare_mixed(args.runtime_root,args.original_plan,args.original_pair,args.output,args.anchor_manifest,args.historical_engine_backup)
    elif args.command == 'inspect':
        value, _, _ = validate_mixed(args.manifest,args.runtime_root)
        result = {'status':'prepared_not_started','manifest_sha256':value['sha256'],'provider_calls':0}
    else: result = run_mixed(args.manifest,args.arm,args.runtime_root,args.authorization)
    print(json.dumps(result,indent=2))
if __name__ == '__main__': main()
