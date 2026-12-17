#!/usr/bin/env python3
"""Run one explicitly approved Sol pilot pair; never retries or advances another pair."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from v3.sol_pilot_execution import run_pilot

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',required=True)
    parser.add_argument('--authorization',required=True)
    parser.add_argument('--practice-gate')
    parser.add_argument('--port',type=int,default=8763)
    args=parser.parse_args()
    try:
        result=run_pilot(args.manifest,args.authorization,practice_gate=args.practice_gate,port=args.port)
    except Exception:
        print(json.dumps({'status':'stopped','reason':'Pilot did not complete. Inspect saved records before any further action; no automatic retry.'}))
        raise SystemExit(1)
    print(json.dumps(result,indent=2))
if __name__=='__main__': main()
