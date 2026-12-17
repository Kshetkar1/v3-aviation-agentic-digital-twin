#!/usr/bin/env python3
"""Run exactly one authorized development comparison operation."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from v3.improvement_comparison import run_operation, VARIANTS, CONDITIONS

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest',required=True);p.add_argument('--authorization',required=True)
    p.add_argument('--runtime',required=True);p.add_argument('--variant',choices=VARIANTS,required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--condition',choices=CONDITIONS);mode.add_argument('--evaluate',action='store_true')
    p.add_argument('--port',type=int,default=8763)
    a=p.parse_args()
    try:result=run_operation(a.manifest,a.authorization,a.runtime,a.variant,a.condition,port=a.port)
    except Exception:
        print(json.dumps({'status':'stopped','reason':'Inspect preserved comparison records before any further action; no retry performed.'}))
        raise SystemExit(1)
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
